"""Environment preflight: report facts, never hide missing tooling."""

from __future__ import annotations

import importlib.metadata
import os
import platform
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from cfturbo_mcp.config import ServerConfig
from cfturbo_mcp.modules.cfturbo.ports import TerminalPort
from cfturbo_mcp.modules.preflight.ports import StorageDiagnosticsPort
from cfturbo_mcp.version import SERVICE_NAME, __version__

CheckStatus = Literal["ok", "info", "warning", "error"]


class Check(BaseModel):
    id: str
    status: CheckStatus
    summary: str
    detail: str | None = None


class ApplicationProbe(BaseModel):
    id: str
    configured_path: str | None
    exists: bool
    size_bytes: int | None = None
    required: bool = True


class PreflightReport(BaseModel):
    service_name: str = SERVICE_NAME
    service_version: str = __version__
    checked_at: str
    overall: Literal["ready", "degraded", "blocked"]
    python: str
    platform: str
    state_dir: str
    database: str
    job_count: int
    applications: list[ApplicationProbe]
    checks: list[Check]
    capabilities: dict[str, bool]
    terminal_bridge: dict[str, object] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)


def _probe(probe_id: str, path: Path | None, *, required: bool) -> ApplicationProbe:
    if path is None:
        return ApplicationProbe(id=probe_id, configured_path=None, exists=False, required=required)
    exists = path.is_file()
    return ApplicationProbe(
        id=probe_id,
        configured_path=str(path),
        exists=exists,
        size_bytes=path.stat().st_size if exists else None,
        required=required,
    )


class PreflightService:
    def __init__(
        self,
        config: ServerConfig,
        terminal: TerminalPort | None = None,
        diagnostics: StorageDiagnosticsPort | None = None,
    ) -> None:
        self.config = config
        self.terminal = terminal
        self.diagnostics = diagnostics

    def run(self) -> PreflightReport:
        cfg = self.config
        checks: list[Check] = []
        notes = [
            (
                "CFturbo runs on demand without a persistent terminal: when a job needs CFturbo, "
                "open Windows Terminal and run the reported manual_command; the one-shot worker "
                "exits and closes its window after the job. Alternatively run persistent_command "
                "once in a manually opened window to serve queued jobs until it is closed; the "
                "installed CFturbo license rejects programmatically created terminals."
            ),
            (
                "Simerics first mesh is performed manually in the GUI; sim_adopt_gui_mesh validates "
                "and registers the saved mesh. Background solving, explicit continuation, derived "
                "operating points/solver settings, raw statistics, fixed-mesh flow curves and NPSH "
                "pressure sweeps are implemented."
            ),
        ]
        blocked = False
        job_store_ok = False
        filesystem_writable = False
        try:
            cfg.ensure_directories()
            checks.append(
                Check(id="state_dir", status="ok", summary="State directory is available", detail=str(cfg.state_dir))
            )
        except OSError as exc:
            blocked = True
            checks.append(
                Check(id="state_dir", status="error", summary="State directory is not writable", detail=str(exc))
            )

        job_count = 0
        if self.diagnostics is None:
            blocked = True
            checks.append(
                Check(
                    id="job_store",
                    status="error",
                    summary="SQLite job store diagnostics are not configured",
                    detail=str(cfg.db_path),
                )
            )
        else:
            storage_evidence = self.diagnostics.inspect()
            job_store_ok = bool(storage_evidence.get("ok"))
            job_count = int(storage_evidence.get("job_count") or 0)
            if job_store_ok:
                checks.append(
                    Check(id="job_store", status="ok", summary="SQLite job store is readable", detail=str(cfg.db_path))
                )
            else:
                blocked = True
                checks.append(
                    Check(
                        id="job_store",
                        status="error",
                        summary="SQLite job store failed",
                        detail=str(storage_evidence.get("error") or "unknown error"),
                    )
                )

        try:
            probe = cfg.state_dir / f".preflight-{os.getpid()}.tmp"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            filesystem_writable = True
            checks.append(Check(id="filesystem_write", status="ok", summary="State directory is writable"))
        except OSError as exc:
            blocked = True
            checks.append(
                Check(id="filesystem_write", status="error", summary="Cannot write in state directory", detail=str(exc))
            )

        try:
            mcp_version = importlib.metadata.version("mcp")
            checks.append(
                Check(id="mcp_runtime", status="ok", summary=f"Python {platform.python_version()}, mcp {mcp_version}")
            )
        except importlib.metadata.PackageNotFoundError:
            checks.append(Check(id="mcp_runtime", status="warning", summary="mcp distribution metadata not found"))

        applications = [
            _probe("cfturbo", cfg.cfturbo_exe, required=True),
            _probe("simerics_mp_plus", cfg.simerics_plus_exe, required=True),
            _probe("simerics_mp", cfg.simerics_mp_exe, required=False),
        ]
        for app in applications:
            if app.exists:
                checks.append(
                    Check(
                        id=f"app.{app.id}",
                        status="ok",
                        summary=f"{app.id} executable found ({app.size_bytes} bytes)",
                        detail=app.configured_path,
                    )
                )
            elif app.required:
                checks.append(
                    Check(
                        id=f"app.{app.id}",
                        status="error",
                        summary=f"{app.id} executable is missing",
                        detail=app.configured_path or "No path configured",
                    )
                )
            else:
                checks.append(
                    Check(
                        id=f"app.{app.id}",
                        status="info",
                        summary=f"Optional {app.id} executable not present",
                        detail=app.configured_path or "No path configured",
                    )
                )

        terminal_health: dict[str, object]
        if self.terminal is None:
            terminal_health = {"status": "unavailable", "detail": "terminal broker not configured"}
            checks.append(
                Check(
                    id="terminal_bridge",
                    status="warning",
                    summary="CFturbo interactive terminal bridge is not configured",
                )
            )
        else:
            terminal_evidence = self.terminal.health()
            terminal_health = terminal_evidence.model_dump(mode="json")
            if terminal_evidence.status in {"ready", "busy"}:
                checks.append(
                    Check(
                        id="terminal_bridge",
                        status="ok",
                        summary=f"CFturbo terminal worker is {terminal_evidence.status}",
                        detail=f"pid={terminal_evidence.pid}, worker={terminal_evidence.worker_id}",
                    )
                )
            elif terminal_evidence.status == "on_demand":
                checks.append(
                    Check(
                        id="terminal_bridge",
                        status="ok",
                        summary="CFturbo is in on-demand mode; no persistent worker is running",
                        detail=str(terminal_evidence.manual_command or terminal_evidence.detail or ""),
                    )
                )
            else:
                checks.append(
                    Check(
                        id="terminal_bridge",
                        status="warning",
                        summary=f"CFturbo terminal worker is {terminal_evidence.status}",
                        detail=(
                            "Inside an interactive Windows Terminal run: "
                            "& <repo>/scripts/terminal_worker.ps1 -StateDir <stateDir> -CFTurboExe <path>"
                        ),
                    )
                )
        terminal_usable = terminal_health.get("status") in {"ready", "busy", "on_demand"}
        apps_by_id = {item.id: item for item in applications}
        simerics_usable = bool(apps_by_id["simerics_mp_plus"].exists and filesystem_writable and job_store_ok)
        cfturbo_usable = bool(apps_by_id["cfturbo"].exists and terminal_usable and job_store_ok)
        capabilities = {
            "mcp.core": True,
            "job_store": job_store_ok and filesystem_writable,
            "artifact_store": filesystem_writable and job_store_ok,
            "cfturbo.batch": cfturbo_usable,
            "simerics.adopt_gui_mesh": simerics_usable,
            "simerics.run": simerics_usable,
            "simerics.curves": simerics_usable,
            "simerics.npsh": simerics_usable,
            "simerics.continue": simerics_usable,
        }
        checks.extend(
            [
                Check(
                    id="capability.cfturbo.batch",
                    status="ok" if capabilities["cfturbo.batch"] else "info",
                    summary=(
                        "CFturbo batch update/export uses a one-shot interactive Windows Terminal "
                        "worker that exits after its job"
                    ),
                ),
                Check(
                    id="capability.simerics",
                    status="ok" if simerics_usable else "info",
                    summary=(
                        "Simerics background solver, result parser, fixed-mesh curves, NPSH sweeps "
                        "and script-only adoption of a manually GUI-built mesh are implemented"
                    ),
                ),
            ]
        )

        has_app_warning = any(item.status == "error" for item in checks) and not blocked
        overall: Literal["ready", "degraded", "blocked"]
        if blocked:
            overall = "blocked"
        elif has_app_warning or any(not value for value in capabilities.values()):
            overall = "degraded"
        else:
            overall = "ready"
        return PreflightReport(
            checked_at=datetime.now(UTC).isoformat(),
            overall=overall,
            python=platform.python_version(),
            platform=platform.platform(),
            state_dir=str(cfg.state_dir),
            database=str(cfg.db_path),
            job_count=job_count,
            applications=applications,
            checks=checks,
            capabilities=capabilities,
            notes=notes,
            terminal_bridge=terminal_health,
        )
