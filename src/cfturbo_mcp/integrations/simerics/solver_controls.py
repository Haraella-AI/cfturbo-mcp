"""Whitelisted, unitless Simerics solver-setting edits on a GUI-saved SPRO."""

from __future__ import annotations

import math
import re
from typing import Any

VELOCITY_SCHEMES = {"upwind", "2ndorderupwind"}
PRESSURE_SCHEMES = {"upwind", "2ndorderupwind"}
CAVITATION_MODELS = {"const_gas_mass_frac", "var_gas_mass_frac"}


def _module_tag(text: str, kind: str) -> tuple[int, int, str]:
    match = re.search(rf'<module\b[^>]*\btype\s*=\s*"{re.escape(kind)}"[^>]*>', text, re.S)
    if not match:
        raise ValueError(f"module type {kind!r} was not found")
    return match.start(), match.end(), match.group(0)


def inspect_solver_settings(text: str) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for kind in ("share", "flow", "cavitation", "turbulence"):
        try:
            _, _, tag = _module_tag(text, kind)
        except ValueError:
            continue
        attrs = {}
        for key in (
            "iteration",
            "save_result_interval",
            "relaxation",
            "numeric_scheme",
            "model",
            "converge_criterion",
            "state",
        ):
            match = re.search(rf'\b{key}\s*=\s*"([^"]*)"', tag)
            if match:
                attrs[key] = match.group(1)
        result[kind] = attrs
    return result


def _set_attribute(tag: str, key: str, value: str) -> str:
    pattern = re.compile(rf'(\b{re.escape(key)}\s*=\s*")([^"]*)(")')
    if pattern.search(tag):
        return pattern.sub(rf"\g<1>{value}\g<3>", tag, count=1)
    # Insert before the closing > or />.
    closing = "/>" if tag.rstrip().endswith("/>") else ">"
    body = tag.rstrip()[: -len(closing)]
    return f'{body} {key}="{value}"{closing}'


def apply_solver_updates(text: str, updates: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """updates keys: flow_relaxation_velocity/pressure (0..1),
    flow_numeric_velocity/pressure, cavitation_model."""
    if not updates:
        raise ValueError("at least one solver setting is required")
    current = inspect_solver_settings(text)
    flow = current.get("flow", {})
    if any(
        key in updates
        for key in (
            "flow_relaxation_velocity",
            "flow_relaxation_pressure",
            "flow_numeric_velocity",
            "flow_numeric_pressure",
        )
    ):
        _, _, flow_tag = _module_tag(text, "flow")
        relaxation = str(flow.get("relaxation", "0 0")).split()
        schemes = str(flow.get("numeric_scheme", "upwind upwind")).split()
        while len(relaxation) < 2:
            relaxation.append("0")
        while len(schemes) < 2:
            schemes.append("upwind")
        for key, index in (("flow_relaxation_velocity", 0), ("flow_relaxation_pressure", 1)):
            if key in updates and updates[key] is not None:
                value = float(updates[key])
                if not math.isfinite(value) or not 0 <= value <= 1:
                    raise ValueError(f"{key} must be between 0 and 1")
                relaxation[index] = format(value, ".12g")
        for key, index, allowed in (
            ("flow_numeric_velocity", 0, VELOCITY_SCHEMES),
            ("flow_numeric_pressure", 1, PRESSURE_SCHEMES),
        ):
            if key in updates and updates[key] is not None:
                if updates[key] not in allowed:
                    raise ValueError(f"{key} must be one of {sorted(allowed)}")
                schemes[index] = updates[key]
        flow_tag = _set_attribute(flow_tag, "relaxation", " ".join(relaxation))
        flow_tag = _set_attribute(flow_tag, "numeric_scheme", " ".join(schemes))
        # Replace the original module tag precisely.
        original = re.search(r'<module\b[^>]*\btype\s*=\s*"flow"[^>]*>', text, re.S)
        assert original is not None
        text = text[: original.start()] + flow_tag + text[original.end() :]
    if updates.get("cavitation_model") is not None:
        model = updates["cavitation_model"]
        if model not in CAVITATION_MODELS:
            raise ValueError(f"cavitation_model must be one of {sorted(CAVITATION_MODELS)}")
        _, _, cav_tag = _module_tag(text, "cavitation")
        new_tag = _set_attribute(cav_tag, "model", model)
        match = re.search(r'<module\b[^>]*\btype\s*=\s*"cavitation"[^>]*>', text, re.S)
        assert match is not None
        text = text[: match.start()] + new_tag + text[match.end() :]
    return text, inspect_solver_settings(text)
