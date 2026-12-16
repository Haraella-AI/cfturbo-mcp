import json

from cfturbo_mcp.__main__ import main
from cfturbo_mcp.composition import build_runtime
from cfturbo_mcp.config import ServerConfig


def _cfg(tmp_path, *, apps=True):
    cft = tmp_path / "apps" / "CFturbo.exe"
    plus = tmp_path / "apps" / "SimericsMP+.exe"
    mp = tmp_path / "apps" / "SimericsMP.exe"
    if apps:
        cft.parent.mkdir(parents=True, exist_ok=True)
        for exe in (cft, plus, mp):
            exe.write_bytes(b"MZ" + b"0" * 32)
    return ServerConfig.from_values(
        state_dir=tmp_path / "state",
        cfturbo_exe=cft,
        simerics_plus_exe=plus,
        simerics_mp_exe=mp,
    )


def test_preflight_reports_installed_apps_storage_and_honest_capabilities(tmp_path):
    runtime = build_runtime(_cfg(tmp_path))
    report = runtime.preflight.run()
    data = report.model_dump(mode="json")
    json.dumps(data)
    assert report.overall == "ready"
    assert report.job_count == 0
    assert {item.id: item.exists for item in report.applications} == {
        "cfturbo": True,
        "simerics_mp_plus": True,
        "simerics_mp": True,
    }
    checks = {item.id: item.status for item in report.checks}
    assert checks["state_dir"] == "ok"
    assert checks["filesystem_write"] == "ok"
    assert checks["job_store"] == "ok"
    assert checks["app.cfturbo"] == "ok"
    assert checks["app.simerics_mp_plus"] == "ok"
    assert report.capabilities["mcp.core"] is True
    assert report.capabilities["cfturbo.batch"] is True
    assert report.capabilities["simerics.run"] is True
    assert report.capabilities["simerics.adopt_gui_mesh"] is True
    assert report.capabilities["simerics.curves"] is True
    assert checks["terminal_bridge"] == "ok"
    assert report.terminal_bridge["status"] == "on_demand"


def test_preflight_reports_missing_required_app_without_crashing(tmp_path):
    cfg = _cfg(tmp_path, apps=False)
    report = build_runtime(cfg).preflight.run()
    statuses = {item.id: item.status for item in report.checks}
    assert statuses["app.cfturbo"] == "error"
    assert statuses["app.simerics_mp_plus"] == "error"
    assert report.overall == "degraded"
    assert report.capabilities["cfturbo.batch"] is False
    assert report.capabilities["simerics.adopt_gui_mesh"] is False
    assert report.capabilities["simerics.run"] is False


def test_preflight_command_reports_blocked_instead_of_crashing_on_unusable_state_dir(tmp_path, capsys):
    state_file = tmp_path / "not-a-directory"
    state_file.write_text("occupied", encoding="utf-8")
    assert main(["preflight", "--json", "--state-dir", str(state_file)]) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["overall"] == "blocked"
    checks = {item["id"]: item["status"] for item in report["checks"]}
    assert checks["state_dir"] == "error"
    assert checks["runtime.bootstrap"] == "error"
    assert report["capabilities"]["simerics.run"] is False
    assert report["capabilities"]["cfturbo.batch"] is False


def test_preflight_capabilities_are_gated_by_corrupt_job_store(tmp_path):
    runtime = build_runtime(_cfg(tmp_path))
    runtime.preflight.diagnostics.inspect = lambda: {
        "ok": False,
        "job_count": 0,
        "error": "database disk image is malformed",
    }
    report = runtime.preflight.run()
    assert report.overall == "blocked"
    assert report.capabilities["job_store"] is False
    assert report.capabilities["simerics.run"] is False
    assert report.capabilities["simerics.curves"] is False
    assert report.capabilities["simerics.npsh"] is False
    assert report.capabilities["cfturbo.batch"] is False
    assert "simerics.npsh" in report.capabilities and report.capabilities["simerics.continue"] is False
    assert "NPSH pressure sweeps are implemented" in " ".join(report.notes)
