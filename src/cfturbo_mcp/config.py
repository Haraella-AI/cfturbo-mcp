"""Runtime configuration for the stdio MCP server.

The DSH plugin passes the same options that a developer can pass to
``python -m cfturbo_mcp serve --stdio``.  No configuration is read from the
DSH profile and no state is stored inside the plugin directory.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CFTURBO = Path(r"C:\Program Files\CFturbo 2026.2.2\CFturbo.exe")
DEFAULT_SIMERICS_PLUS = Path(r"C:\Program Files\Simerics\SimericsMP+.exe")
DEFAULT_SIMERICS_MP = Path(r"C:\Program Files\Simerics\SimericsMP.exe")


def _default_state_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / "cfturbo-mcp"
    return Path.home() / ".cfturbo-mcp"


def _pick(explicit: str | os.PathLike[str] | None, env_name: str, default: Path | None) -> Path | None:
    value = explicit if explicit is not None else os.environ.get(env_name)
    if value is None or str(value).strip() == "":
        return default
    return Path(str(value)).expanduser()


@dataclass(frozen=True, slots=True)
class ServerConfig:
    """Resolved, immutable server configuration.

    Paths are resolved at startup and never inferred from the current working
    directory.  The executable paths may point to missing files: the service
    still starts so ``env_preflight`` can explain what needs to be fixed.
    """

    state_dir: Path
    cfturbo_exe: Path | None
    simerics_plus_exe: Path | None
    simerics_mp_exe: Path | None
    log_level: str = "INFO"
    retention_days: int = 30
    derived_retention_days: int = 30

    def __post_init__(self) -> None:
        if self.log_level.upper() not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("log_level must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        for name in ("retention_days", "derived_retention_days"):
            if not 0 <= getattr(self, name) <= 3650:
                raise ValueError(f"{name} must be between 0 and 3650")

    @property
    def db_path(self) -> Path:
        return self.state_dir / "mcp.sqlite3"

    @property
    def jobs_dir(self) -> Path:
        return self.state_dir / "jobs"

    @property
    def artifacts_dir(self) -> Path:
        return self.state_dir / "artifacts"

    @property
    def runtime_dir(self) -> Path:
        return self.state_dir / "runtime"

    @property
    def logs_dir(self) -> Path:
        return self.state_dir / "logs"

    def ensure_directories(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        for directory in (self.jobs_dir, self.artifacts_dir, self.runtime_dir, self.logs_dir):
            directory.mkdir(parents=True, exist_ok=True)

    @classmethod
    def from_values(
        cls,
        *,
        state_dir: str | os.PathLike[str] | None = None,
        cfturbo_exe: str | os.PathLike[str] | None = None,
        simerics_plus_exe: str | os.PathLike[str] | None = None,
        simerics_mp_exe: str | os.PathLike[str] | None = None,
        log_level: str = "INFO",
        retention_days: int | str | None = None,
        derived_retention_days: int | str | None = None,
    ) -> ServerConfig:
        state = _pick(state_dir, "CFTURBO_MCP_STATE_DIR", _default_state_dir())
        assert state is not None
        simerics_plus = _pick(simerics_plus_exe, "CFTURBO_MCP_SIMERICS_PLUS_EXE", DEFAULT_SIMERICS_PLUS)
        simerics_mp = _pick(simerics_mp_exe, "CFTURBO_MCP_SIMERICS_MP_EXE", DEFAULT_SIMERICS_MP)
        cfturbo = _pick(cfturbo_exe, "CFTURBO_MCP_CFTURBO_EXE", DEFAULT_CFTURBO)
        retention = retention_days if retention_days is not None else os.environ.get("CFTURBO_MCP_RETENTION_DAYS", "30")
        retention_value = int(retention)
        derived = (
            derived_retention_days
            if derived_retention_days is not None
            else os.environ.get("CFTURBO_MCP_DERIVED_RETENTION_DAYS")
        )
        return cls(
            state_dir=state.resolve(),
            cfturbo_exe=cfturbo.resolve() if cfturbo else None,
            simerics_plus_exe=simerics_plus.resolve() if simerics_plus else None,
            simerics_mp_exe=simerics_mp.resolve() if simerics_mp else None,
            log_level=log_level.upper(),
            retention_days=retention_value,
            derived_retention_days=int(derived) if derived is not None else retention_value,
        )
