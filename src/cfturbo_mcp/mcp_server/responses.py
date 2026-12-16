"""Shared MCP presentation helpers for submission acknowledgements and errors."""

from __future__ import annotations

from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from cfturbo_mcp.domain.errors import CftError
from cfturbo_mcp.domain.jobs import JobRecord


def submitted_job(
    job: JobRecord,
    *,
    include_terminal: bool = False,
    terminal_command: str | None = None,
) -> dict[str, Any]:
    view: dict[str, Any] = {
        "job_id": job.id,
        "state": job.state.value,
        "operation": job.operation,
        "resource": job.resource,
        "status_tool": "job_get",
        "next_poll_ms": 1000,
    }
    if include_terminal:
        view["terminal_mode"] = "on_demand"
        view["terminal_command"] = terminal_command
    return view


def tool_error(exc: CftError) -> ToolError:
    return ToolError(f"{exc.code}: {exc.message}")
