from cfturbo_mcp.config import ServerConfig


def test_explicit_values_override_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_STATE_DIR", str(tmp_path / "env-state"))
    cfg = ServerConfig.from_values(
        state_dir=tmp_path / "explicit",
        cfturbo_exe=tmp_path / "CFturbo.exe",
        simerics_plus_exe=tmp_path / "SimericsMP+.exe",
        simerics_mp_exe=tmp_path / "SimericsMP.exe",
        threads=6,
    )
    assert cfg.state_dir == (tmp_path / "explicit").resolve()
    assert cfg.cfturbo_exe == (tmp_path / "CFturbo.exe").resolve()
    assert cfg.threads == 6
    cfg.ensure_directories()
    assert cfg.jobs_dir.is_dir()
    assert cfg.artifacts_dir.is_dir()


def test_invalid_threads_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("CFTURBO_MCP_STATE_DIR", str(tmp_path))
    try:
        ServerConfig.from_values(threads=0)
    except ValueError as exc:
        assert "threads" in str(exc)
    else:
        raise AssertionError("threads=0 should fail")
