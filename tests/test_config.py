from cfturbo_mcp.config import ServerConfig


def test_explicit_values_override_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_STATE_DIR", str(tmp_path / "env-state"))
    cfg = ServerConfig.from_values(
        state_dir=tmp_path / "explicit",
        cfturbo_exe=tmp_path / "CFturbo.exe",
        simerics_plus_exe=tmp_path / "SimericsMP+.exe",
        simerics_mp_exe=tmp_path / "SimericsMP.exe",
    )
    assert cfg.state_dir == (tmp_path / "explicit").resolve()
    assert cfg.cfturbo_exe == (tmp_path / "CFturbo.exe").resolve()
    assert cfg.retention_days == 30
    cfg.ensure_directories()
    assert cfg.jobs_dir.is_dir()
    assert cfg.artifacts_dir.is_dir()


def test_invalid_log_level_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_STATE_DIR", str(tmp_path))
    try:
        ServerConfig.from_values(log_level="LOUD")
    except ValueError as exc:
        assert "log_level" in str(exc)
    else:
        raise AssertionError("invalid log level should fail")


def test_invalid_retention_days_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_STATE_DIR", str(tmp_path))
    try:
        ServerConfig.from_values(retention_days=-1)
    except ValueError as exc:
        assert "retention_days" in str(exc)
    else:
        raise AssertionError("negative retention should fail")


def test_derived_retention_is_frozen_in_config(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("CFTURBO_MCP_DERIVED_RETENTION_DAYS", "7")
    cfg = ServerConfig.from_values(retention_days=30)
    assert cfg.retention_days == 30
    assert cfg.derived_retention_days == 7
    monkeypatch.setenv("CFTURBO_MCP_DERIVED_RETENTION_DAYS", "99")
    assert cfg.derived_retention_days == 7
