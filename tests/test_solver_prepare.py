from __future__ import annotations

from pathlib import Path

import pytest

from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.integrations.simerics.solver_controls import apply_solver_updates, inspect_solver_settings

ROOT = Path(__file__).resolve().parents[1]


def test_solver_whitelist_roundtrip_and_validation():
    text = (ROOT / "validation/evidence/milestone4-simerics/gui-saved.spro").read_text(encoding="utf-8")
    initial = inspect_solver_settings(text)
    assert initial["flow"]["relaxation"] == "0 0"
    assert initial["flow"]["numeric_scheme"] == "upwind upwind"
    assert initial["cavitation"]["model"] == "const_gas_mass_frac"
    updated, after = apply_solver_updates(
        text,
        {
            "flow_relaxation_velocity": 0.4,
            "flow_relaxation_pressure": 0.3,
            "flow_numeric_velocity": "2ndorderupwind",
            "flow_numeric_pressure": "upwind",
            "cavitation_model": "var_gas_mass_frac",
        },
    )
    assert after["flow"]["relaxation"] == "0.4 0.3"
    assert after["flow"]["numeric_scheme"] == "2ndorderupwind upwind"
    assert after["cavitation"]["model"] == "var_gas_mass_frac"
    with pytest.raises(ValueError, match="between 0 and 1"):
        apply_solver_updates(text, {"flow_relaxation_velocity": 1.2})
    with pytest.raises(ValueError, match="must be one of"):
        apply_solver_updates(text, {"flow_numeric_velocity": "unknown"})
    with pytest.raises(ValueError, match="at least one"):
        apply_solver_updates(text, {})


def test_prepare_case_snapshot_for_gui_saved_fixture(tmp_path):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    # Build a minimal GUI-saved fixture with a real include file.
    spro = source_dir / "input.spro"
    spro.write_text(
        '<simulation program="Simerics MP+" version="6.1.2"><expressions>vflow_out = 0.15\n</expressions>'
        '<include file="input.sgrd"/><module type="share" iteration="10" save_result_interval="10"/>'
        '<module type="flow" relaxation="0 0" numeric_scheme="upwind upwind"/>'
        '<module type="cavitation" model="const_gas_mass_frac"/></simulation>',
        encoding="utf-8",
    )
    (source_dir / "input.sgrd").write_bytes(b"mesh-fixture")
    service = build_runtime(ServerConfig.from_values(state_dir=tmp_path / "state")).simerics
    result = service.prepare_case(str(spro))
    assert result["mesh_ready"] is True
    assert "next_step" not in result
    assert result["sgrd_sha256"] == result["sgrd_sha256"].lower() and len(result["sgrd_sha256"]) == 64
    assert Path(result["case_spro"]).is_file() and Path(result["mesh_sgrd"]).is_file()
    assert result["case_dir"] != str(source_dir)
    assert Path(result["case_spro"]).read_bytes() == spro.read_bytes()
