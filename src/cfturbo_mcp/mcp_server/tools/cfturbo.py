"""CFturbo design-point update and Simerics export tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError
from cfturbo_mcp.domain.jobs import JobRecord


def _submitted(job: JobRecord, runtime: Runtime) -> dict[str, Any]:
    return {
        "job_id": job.id,
        "state": job.state.value,
        "operation": job.operation,
        "resource": job.resource,
        "status_tool": "job_get",
        "next_poll_ms": 1000,
        "terminal_mode": "on_demand",
        "terminal_command": runtime.terminal.manual_command(),
    }


def register_cfturbo_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="cft_parameters",
        description=(
            "List the unit-explicit CFturbo design parameters accepted by cft_apply_updates for this server version."
        ),
    )
    def cft_parameters() -> dict[str, Any]:
        return runtime.cfturbo.parameters()

    @server.tool(
        name="cft_apply_updates",
        description=(
            "Submit a CFturbo batch update of design-point parameters. Pins the source project's "
            "hash, copies it into an isolated job and returns a job_id plus terminal_command "
            "immediately. Open Windows Terminal and run terminal_command to execute the one-shot "
            "worker; the window closes after the job. Validates realized values in .cft-res."
        ),
    )
    def cft_apply_updates(
        source_cft: Annotated[str, Field(description="Absolute path to an existing CFturbo .cft project")],
        updates: Annotated[
            dict[str, float],
            Field(description="Map of semantic parameter ids from cft_parameters to values in each id's declared unit"),
        ],
        timeout_s: Annotated[
            int, Field(ge=5, le=900, description="Maximum wall time for the CFturbo batch process")
        ] = 120,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_update(source_cft, updates, timeout_s=timeout_s)
            return _submitted(job, runtime)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="cft_export_simerics",
        description=(
            "Submit a CFturbo Simerics export and return a job_id plus terminal_command immediately. "
            "Run terminal_command in a manually opened Windows Terminal; the one-shot worker exits "
            "after the job. Validates the pinned source, completion log and generated .spro/.sdsp/STL files."
        ),
    )
    def cft_export_simerics(
        source_cft: Annotated[str, Field(description="Absolute path to an existing CFturbo .cft project to export")],
        timeout_s: Annotated[
            int, Field(ge=5, le=900, description="Maximum wall time for the CFturbo export process")
        ] = 240,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_export(source_cft, timeout_s=timeout_s)
            return _submitted(job, runtime)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
