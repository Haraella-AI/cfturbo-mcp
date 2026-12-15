"""Model-facing output hygiene: never expose legacy tool-authored verdicts."""

from __future__ import annotations

from typing import Any

# Keys emitted by pre-boundary versions that encoded policy/judgment rather than facts.
LEGACY_MODEL_VERDICT_KEYS = frozenset(
    {
        "convergence_status",
        "engineering_performance_claim",
        "quality_flags",
        "stability_ok",
        "mass_balance_ok",
        "curve_status",
        "npsh_screening",
        "npsh_point_status",
        "threshold_percent",
        "engineering_converged",
    }
)


def strip_legacy_model_verdicts(value: Any) -> Any:
    """Recursively remove old verdict fields from persisted results at read time.

    Historical SQLite rows are left untouched for auditability; only model-facing
    tool output is sanitized. Newly produced results contain none of these keys.
    """
    if isinstance(value, dict):
        return {
            key: strip_legacy_model_verdicts(item)
            for key, item in value.items()
            if key not in LEGACY_MODEL_VERDICT_KEYS
        }
    if isinstance(value, list):
        return [strip_legacy_model_verdicts(item) for item in value]
    return value
