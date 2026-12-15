"""Version-checked, unit-explicit CFturbo parameters for the first real tools.

Only parameters exercised by golden runs are listed.  New parameters should
be added here (or in a future version-matched registry), never as arbitrary
raw XML paths from an MCP caller.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass


@dataclass(frozen=True, slots=True)
class CftParameterSpec:
    id: str
    parent: tuple[str, ...]
    xml_tag: str
    xml_type: str
    unit: str
    caption: str
    description: str
    scale_to_internal: float = 1.0
    positive: bool = True

    def to_internal(self, value: float) -> float:
        number = float(value)
        if not math.isfinite(number):
            raise ValueError(f"{self.id} must be finite")
        if self.positive and number <= 0:
            raise ValueError(f"{self.id} must be greater than zero")
        return number * self.scale_to_internal

    def from_internal(self, value: float) -> float:
        return float(value) / self.scale_to_internal

    def public_dict(self) -> dict[str, object]:
        data = asdict(self)
        data.pop("scale_to_internal")
        data["parent"] = ".".join(self.parent)
        data["constraint"] = "> 0" if self.positive else "finite"
        return data


PARAMETERS: tuple[CftParameterSpec, ...] = (
    CftParameterSpec(
        id="design.flow_rate_m3s",
        parent=("DesignPoint_Pump",),
        xml_tag="QFlow",
        xml_type="Float",
        unit="m³/s",
        caption="Volume flow",
        description="Volumetric flow at the machine design point, in m³/s.",
    ),
    CftParameterSpec(
        id="design.flow_rate_m3h",
        parent=("DesignPoint_Pump",),
        xml_tag="QFlow",
        xml_type="Float",
        unit="m³/h",
        caption="Volume flow",
        description="Volumetric flow at the design point, in m³/h. Converted to CFturbo's internal m³/s.",
        scale_to_internal=1.0 / 3600.0,
    ),
    CftParameterSpec(
        id="design.head_m",
        parent=("DesignPoint_Pump",),
        xml_tag="Head",
        xml_type="Float",
        unit="m",
        caption="Head",
        description="Pump design head in metres.",
    ),
)

PARAMETERS_BY_ID = {item.id: item for item in PARAMETERS}
# XML metadata describes the canonical internal-unit element (m³/s for QFlow).
PARAMETERS_BY_ELEMENT = {
    (item.parent, item.xml_tag): item for item in PARAMETERS if item.scale_to_internal == 1.0
}


def canonicalize_updates(updates: dict[str, float]) -> tuple[dict[tuple[tuple[str, ...], str], float], list[str]]:
    """Validate semantic ids and return internal values keyed by XML element.

    Unit aliases that map to the same element are rejected when both are sent
    in one request, avoiding ambiguous last-writer-wins behaviour.
    """
    if not updates:
        raise ValueError("updates must contain at least one parameter")
    unknown = sorted(set(updates) - set(PARAMETERS_BY_ID))
    if unknown:
        raise ValueError("unknown parameter id(s): " + ", ".join(unknown))
    canonical: dict[tuple[tuple[str, ...], str], float] = {}
    for key, value in updates.items():
        spec = PARAMETERS_BY_ID[key]
        element = (spec.parent, spec.xml_tag)
        if element in canonical:
            raise ValueError(f"{key} conflicts with another alias for the same CFturbo element")
        canonical[element] = spec.to_internal(value)
    return canonical, list(updates)


def realize_requested(
    requested_keys: list[str], realized_internal: dict[str, float]
) -> dict[str, float]:
    realized: dict[str, float] = {}
    for key in requested_keys:
        spec = PARAMETERS_BY_ID[key]
        if spec.xml_tag in realized_internal:
            realized[key] = spec.from_internal(realized_internal[spec.xml_tag])
    return realized
