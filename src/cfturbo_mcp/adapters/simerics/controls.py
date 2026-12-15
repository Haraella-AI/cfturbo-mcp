"""Whitelisted edits to user-visible CFturbo expressions in a GUI-saved SPRO."""

from __future__ import annotations

import math
import re
from typing import Any

# API id -> (expression, multiplicative conversion to the expression's unit)
OPERATING_POINT = {
    "flow_rate_m3s": ("vflow_out", 1.0),
    "flow_rate_m3h": ("vflow_out", 1.0 / 3600.0),
    "inlet_total_pressure_pa": ("pt_in", 1.0),
    "rotational_speed_rpm": ("Omega2", 1.0),
}


def apply_expression_updates(text: str, updates: dict[str, float]) -> tuple[str, int]:
    changed = 0
    for expression, value in updates.items():
        pattern = re.compile(rf"(?m)^(\s*{re.escape(expression)}\s*=\s*)[^\r\n]+$")
        matches = list(pattern.finditer(text))
        if len(matches) != 1:
            raise ValueError(f"operating-point expression could not be located exactly once: {expression}")
        match = matches[0]
        replacement = f"{match.group(1)}{format(float(value), '.15g')}"
        text = text[:match.start()] + replacement + text[match.end():]
        changed += 1
    return text, changed


def normalize_operating_point(values: dict[str, float | None]) -> tuple[dict[str, float], dict[str, float]]:
    """Return expression updates and unit-explicit API values; reject alias conflicts."""
    if not any(value is not None for value in values.values()):
        raise ValueError("at least one operating-point value is required")
    expression_updates: dict[str, float] = {}
    echo: dict[str, float] = {}
    for api_key, raw in values.items():
        if raw is None:
            continue
        if api_key not in OPERATING_POINT:
            raise ValueError(f"unsupported operating-point parameter: {api_key}")
        value = float(raw)
        if not math.isfinite(value) or value <= 0:
            raise ValueError(f"{api_key} must be finite and greater than zero")
        expression, scale = OPERATING_POINT[api_key]
        if expression in expression_updates:
            raise ValueError(f"{api_key} conflicts with another unit alias for {expression}")
        expression_updates[expression] = value * scale
        echo[api_key] = value
    return expression_updates, echo
