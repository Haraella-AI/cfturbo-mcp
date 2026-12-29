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

# Geometry facts exported by CFturbo's batch <Output> block. These are read-only
# 1D/geometry results, not writable parameters.
GEOMETRY_CONSTRAINT_KEYS: tuple[str, ...] = (
    "max_sphere_radius_m",
    "blade_to_blade_distance_le_m",
    "blade_to_blade_distance_te_m",
    "hub_to_shroud_distance_te_m",
)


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
    minimum: float | None = None
    maximum: float | None = None
    emit_unit: bool = True
    xml_unit: str | None = None
    array_count: int | None = None
    array_indices: tuple[int, ...] = ()
    array_index: int | None = None
    # Path below CFturboProject in an Updates block.  Most parameters use the
    # project path directly; PolyList wrappers are omitted by CFturbo's batch
    # format, and component nodes are addressed directly.
    batch_parent: tuple[str, ...] | None = None

    @property
    def key(self) -> ParameterKey:
        if self.array_index is not None:
            return (self.parent, f"{self.xml_tag}[{self.array_index}]")
        return (self.parent, self.xml_tag)

    @property
    def realized_key(self) -> str:
        if self.array_index is not None:
            return f"{self.element_key}[{self.array_index}]"
        return self.element_key

    @property
    def element_key(self) -> str:
        return "/".join((*self.parent, self.xml_tag))

    @property
    def effective_batch_parent(self) -> tuple[str, ...]:
        return self.batch_parent if self.batch_parent is not None else self.parent

    @property
    def xml_unit_name(self) -> str:
        return self.xml_unit if self.xml_unit is not None else self.unit

    def validate_external(self, value: object) -> Number:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{self.id} must be numeric")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{self.id} must be finite")
        if self.positive and number <= 0:
            raise ValueError(f"{self.id} must be greater than zero")
        if self.minimum is not None and number < self.minimum:
            raise ValueError(f"{self.id} must be >= {self.minimum:g}")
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
        if self.minimum is not None:
            constraints.append(f">= {self.minimum:g}")
        if self.maximum is not None:
            constraints.append(f"<= {self.maximum:g}")
        data["constraint"] = " and ".join(constraints) if constraints else "finite"
        return data


_DESIGN_POINT = ("DesignPoint_Pump",)
_IMPELLER = ("PolyList_CFturboDesign", "CFturboDesign_RadialImpeller")
_MAIN_DIMENSIONS = (*_IMPELLER, "MainDimensions", "MainDimensionsElement")
_BLADE_PROPERTIES = (*_IMPELLER, "BladeProperties")
_BLADE_ML = (*_BLADE_PROPERTIES, "BladePropsArray", "BladePropsML")
_VOLUTE = ("PolyList_CFturboDesign", "CFturboDesign_OutletVolute")
_SPIRAL_CASING = (*_VOLUTE, "SpiralCasing")
_SPIRAL_BC = (*_VOLUTE, "SpiralCasingBC")
_SPIRAL_DIFF = (*_VOLUTE, "SpiralCasingDiff")
_SPIRAL_CUTWATER = (*_VOLUTE, "SpiralCasingCutwater")
_STATOR = ("PolyList_CFturboDesign", "CFturboDesign_Stator")
_STATOR_MAIN = (*_STATOR, "MainDimensionsElement")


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
    CftParameterSpec(
        id="impeller.blade_angle_le_deg",
        parent=_BLADE_ML,
        xml_tag="Beta1",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Blade angle leading edge",
        description="Uniform blade angle at the leading edge (hub and shroud written equal)",
        group="impeller_blade_angles",
        scale_to_internal=math.pi / 180.0,
        maximum=90.0,
        array_count=5,
        array_indices=(0, 4),
    ),
    CftParameterSpec(
        id="impeller.blade_angle_te_deg",
        parent=_BLADE_ML,
        xml_tag="Beta2",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Blade angle trailing edge",
        description="Uniform blade angle at the trailing edge (hub and shroud written equal)",
        group="impeller_blade_angles",
        scale_to_internal=math.pi / 180.0,
        maximum=90.0,
        array_count=5,
        array_indices=(0, 4),
    ),
    CftParameterSpec(
        id="impeller.blade_angle_le_hub_deg",
        parent=_BLADE_ML,
        xml_tag="Beta1",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Blade angle leading edge",
        description="Blade angle at leading edge, hub span (array index 0)",
        group="impeller_blade_angles",
        scale_to_internal=math.pi / 180.0,
        maximum=90.0,
        array_count=5,
        array_indices=(0, 4),
        array_index=0,
    ),
    CftParameterSpec(
        id="impeller.blade_angle_le_shroud_deg",
        parent=_BLADE_ML,
        xml_tag="Beta1",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Blade angle leading edge",
        description="Blade angle at leading edge, shroud span (array index 4)",
        group="impeller_blade_angles",
        scale_to_internal=math.pi / 180.0,
        maximum=90.0,
        array_count=5,
        array_indices=(0, 4),
        array_index=4,
    ),
    CftParameterSpec(
        id="impeller.blade_angle_te_hub_deg",
        parent=_BLADE_ML,
        xml_tag="Beta2",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Blade angle trailing edge",
        description="Blade angle at trailing edge, hub span (array index 0)",
        group="impeller_blade_angles",
        scale_to_internal=math.pi / 180.0,
        maximum=90.0,
        array_count=5,
        array_indices=(0, 4),
        array_index=0,
    ),
    CftParameterSpec(
        id="impeller.blade_angle_te_shroud_deg",
        parent=_BLADE_ML,
        xml_tag="Beta2",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Blade angle trailing edge",
        description="Blade angle at trailing edge, shroud span (array index 4)",
        group="impeller_blade_angles",
        scale_to_internal=math.pi / 180.0,
        maximum=90.0,
        array_count=5,
        array_indices=(0, 4),
        array_index=4,
    ),
    CftParameterSpec(
        id="volute.swirl_exponent",
        parent=_SPIRAL_CASING,
        xml_tag="SwirlExp",
        xml_type="Float",
        unit="1",
        caption="Swirl exponent",
        description="Swirl exponent of the spiral flow distribution (SpiralCasing/SwirlExp, dimensionless)",
        group="volute_spiral",
        emit_unit=False,
    ),
    CftParameterSpec(
        id="volute.wrap_angle_deg",
        parent=_SPIRAL_CASING,
        xml_tag="Angle",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Spiral wrap angle",
        description="Spiral casing wrap angle (SpiralCasing/Angle, degrees; CFturbo stores radians)",
        group="volute_spiral",
        scale_to_internal=math.pi / 180.0,
        maximum=360.0,
    ),
    CftParameterSpec(
        id="volute.diffuser_diameter_m",
        parent=_SPIRAL_DIFF,
        xml_tag="Diameter",
        xml_type="Float",
        unit="m",
        caption="Diffuser outlet diameter",
        description="Volute outlet diffuser diameter (SpiralCasingDiff/Diameter, m)",
        group="volute_diffuser",
    ),
    CftParameterSpec(
        id="volute.diffuser_growth_ratio",
        parent=_SPIRAL_DIFF,
        xml_tag="GrowthRatio",
        xml_type="Float",
        unit="1",
        caption="Diffuser growth ratio",
        description="Volute outlet diffuser growth ratio (SpiralCasingDiff/GrowthRatio, dimensionless)",
        group="volute_diffuser",
        positive=False,
        minimum=0.0,
        emit_unit=False,
    ),
    CftParameterSpec(
        id="volute.diffuser_height_offset_m",
        parent=_SPIRAL_DIFF,
        xml_tag="HeightOffset",
        xml_type="Float",
        unit="m",
        caption="Diffuser height offset",
        description="Volute outlet diffuser height offset (SpiralCasingDiff/HeightOffset, m)",
        group="volute_diffuser",
        positive=False,
        minimum=0.0,
    ),
    CftParameterSpec(
        id="volute.cutwater_phi_deg",
        parent=_SPIRAL_CUTWATER,
        xml_tag="PhiT0",
        xml_type="Float",
        unit="deg",
        xml_unit="rad",
        caption="Cutwater angular position",
        description=(
            "Volute cutwater (tongue) angular position PhiT0 (SpiralCasingCutwater/PhiT0, "
            "degrees; CFturbo stores radians)"
        ),
        group="volute_cutwater",
        scale_to_internal=math.pi / 180.0,
        positive=False,
        minimum=0.0,
        maximum=360.0,
    ),
    CftParameterSpec(
        id="inlet.loss_coefficient",
        parent=_STATOR_MAIN,
        xml_tag="LossCoefficient",
        xml_type="Float",
        unit="1",
        caption="Inlet loss coefficient",
        description=(
            "Inlet stator loss coefficient (Stator/MainDimensionsElement/LossCoefficient, "
            "dimensionless; applies when StatorLossType=Zeta)"
        ),
        group="inlet_stator",
        positive=False,
        minimum=0.0,
        emit_unit=False,
    ),
)

PARAMETERS_BY_ID = {item.id: item for item in PARAMETERS}
# XML metadata describes the canonical internal-unit element (m³/s for QFlow).
PARAMETERS_BY_ELEMENT: dict[ParameterKey, CftParameterSpec] = {
    item.key: item for item in PARAMETERS if item.scale_to_internal == 1.0 or item.array_count is not None
}
# Elements whose only registered parameter uses a display unit (for example
# draft angles stored internally in radians) still need a representation so
# rendered batch leaves and saved-project cross-checks can address them.
for _item in PARAMETERS:
    if _item.array_count is None and _item.key not in PARAMETERS_BY_ELEMENT:
        PARAMETERS_BY_ELEMENT[_item.key] = _item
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
        if spec.realized_key in realized_internal:
            realized[key] = spec.from_internal(realized_internal[spec.realized_key])
    return realized


def describe_project_values(values: dict[str, Number]) -> dict[str, dict[str, object]]:
    """Present every unit-explicit alias of the actual project values."""
    result: dict[str, dict[str, object]] = {}
    for spec in PARAMETERS:
        if spec.realized_key in values:
            result[spec.id] = {
                "value": spec.from_internal(values[spec.realized_key]),
                "unit": spec.unit,
                "group": spec.group,
                "element": spec.element_key,
            }
    return result


def _blade_angle_unavailability(
    spec: CftParameterSpec, impeller: dict[str, object]
) -> tuple[str | None, object]:
    auto_map = impeller.get("blade_property_auto_update")
    auto_map = auto_map if isinstance(auto_map, dict) else {}
    flag = "AutoUpdate1" if spec.xml_tag == "Beta1" else "AutoUpdate2"
    observed_mode = auto_map.get(flag)
    geometry_mode = impeller.get("blade_geometry_mode")
    beta_mode = impeller.get(
        "blade_mode_leading_edge" if spec.xml_tag == "Beta1" else "blade_mode_trailing_edge"
    )
    spanwise = spec.array_index is not None
    if geometry_mode is not None:
        # Only 3D blade definitions carry a spanwise distribution
        # (BetaMode Linear/User). Cylindrical/Radial/Curved/Straight
        # 2D blades store a single uniform blade angle.
        spanwise_supported = geometry_mode in {"FreeForm", "RuledSurface"}
    else:
        spanwise_supported = beta_mode in {"Linear", "User"}
    if spanwise and not spanwise_supported:
        return "blade_geometry_mode_has_no_spanwise_distribution", (
            geometry_mode if geometry_mode is not None else beta_mode
        )
    if observed_mode is not False and observed_mode is not True:
        return "blade_property_auto_update_mode_unknown", observed_mode
    return None, observed_mode


def _impeller_unavailability(
    spec: CftParameterSpec, impeller: dict[str, object], *, radial_present: bool
) -> tuple[str | None, object]:
    if not radial_present:
        return "radial_impeller_not_present", None
    component_count = impeller.get("component_count")
    component_name = impeller.get("component_name")
    if component_count is not None and component_count != 1:
        # The batch XML addresses one component by its saved Name.
        # Multiple radial impellers would make "first match" ambiguous.
        return "multiple_radial_impellers_not_addressable", None
    if not isinstance(component_name, str) or not component_name.strip():
        return "impeller_component_name_missing", None
    if spec.id in {
        "impeller.outlet_diameter_m",
        "impeller.outlet_width_m",
        "impeller.suction_diameter_m",
        "impeller.hub_diameter_m",
    }:
        observed_mode = impeller.get("main_dimensions_auto_update")
        if observed_mode is True:
            return "main_dimensions_auto_update_enabled", observed_mode
        if observed_mode is not False:
            return "main_dimensions_auto_update_mode_unknown", observed_mode
        return None, observed_mode
    if spec.id.startswith("impeller.blade_angle_"):
        return _blade_angle_unavailability(spec, impeller)
    return None, None


def _component_unavailability(
    component: dict[str, object],
    *,
    kind: str,
    plural_reason: str,
    unnamed_reason: str,
    auto_update_reason: str | None = None,
) -> tuple[str | None, object]:
    """Check component presence, uniqueness, saved Name and an optional mode flag."""
    if component.get("present") is not True:
        return f"{kind}_not_present", None
    component_count = component.get("component_count")
    component_name = component.get("component_name")
    if component_count is not None and component_count != 1:
        return plural_reason, None
    if not isinstance(component_name, str) or not component_name.strip():
        return unnamed_reason, None
    if auto_update_reason is not None:
        observed_mode = component.get("auto_update")
        if observed_mode is None:
            return auto_update_reason, None
        return None, observed_mode
    return None, None


def _inlet_unavailability(
    spec: CftParameterSpec, inlet: dict[str, object]
) -> tuple[str | None, object]:
    reason, observed_mode = _component_unavailability(
        inlet,
        kind="inlet",
        plural_reason="multiple_inlets_not_addressable",
        unnamed_reason="inlet_component_name_missing",
    )
    if reason is not None:
        return reason, observed_mode
    if spec.id == "inlet.loss_coefficient":
        loss_type = inlet.get("loss_type")
        if loss_type != "Zeta":
            return "unsupported_stator_loss_type_for_loss_coefficient", loss_type
    return None, None


def _parameter_unavailability(
    spec: CftParameterSpec,
    values: dict[str, Number],
    design_point: dict[str, object],
    impeller: dict[str, object],
    volute: dict[str, object],
    inlet: dict[str, object],
    *,
    radial_present: bool,
) -> tuple[str | None, object]:
    """Return (reason, observed_mode) for one parameter, or (None, None) when available."""
    if spec.element_key not in values and spec.realized_key not in values:
        return "element_not_present_in_saved_project", None
    if spec.id.startswith("design.flow_rate_") or spec.id == "design.head_m":
        if spec.id == "design.head_m":
            observed_mode = design_point.get("energy_mode")
            if observed_mode != "Head":
                return "unsupported_energy_mode_for_head_parameter", observed_mode
        else:
            observed_mode = design_point.get("flow_mode")
            if observed_mode != "Volume flow (total)":
                return "unsupported_flow_mode_for_volume_flow_parameter", observed_mode
        return None, observed_mode
    if spec.id.startswith("impeller."):
        return _impeller_unavailability(spec, impeller, radial_present=radial_present)
    if spec.id.startswith("volute."):
        return _component_unavailability(
            volute,
            kind="volute",
            plural_reason="multiple_volutes_not_addressable",
            unnamed_reason="volute_component_name_missing",
            auto_update_reason="volute_auto_update_mode_unknown",
        )
    if spec.id.startswith("inlet."):
        return _inlet_unavailability(spec, inlet)
    return None, None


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
    volute = observed.get("volute")
    volute = volute if isinstance(volute, dict) else {}
    inlet = observed.get("inlet")
    inlet = inlet if isinstance(inlet, dict) else {}
    radial_present = impeller.get("present") is True
    available: list[dict[str, object]] = []
    unavailable: list[dict[str, object]] = []
    for spec in PARAMETERS:
        reason, observed_mode = _parameter_unavailability(
            spec,
            values,
            design_point,
            impeller,
            volute,
            inlet,
            radial_present=radial_present,
        )
        if reason is None:
            entry = {
                "id": spec.id,
                "unit": spec.unit,
                "group": spec.group,
                "element": spec.element_key,
            }
            if observed_mode is True:
                entry["requires_unlock"] = True
            available.append(entry)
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
        "target_component": (
            {
                "tag": "CFturboDesign_RadialImpeller",
                "name": impeller.get("component_name"),
                "index": impeller.get("component_index"),
            }
            if radial_present
            else None
        ),
        "basis": (
            "registered element present in the saved project and recognized CFturbo "
            "2026.2 radial-pump modes, addressed using the component Name actually saved "
            "in the project; software capability only"
        ),
    }
