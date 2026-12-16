"""CFturbo design-point update and Simerics export tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.designs import DESIGN_ID_PATTERN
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
            "Submit a CFturbo batch update of registered, unit-explicit design/hydraulic parameters. "
            "Provide source_cft directly, or parent_design_id to use its immutable stored snapshot. "
            "When parent_design_id is supplied the successful result is recorded as a child design "
            "with the requested/realized/adjusted values and job id; a pinned source_cft may also be "
            "supplied if its bytes match the parent. Returns a job_id and terminal_command; execute "
            "that command in a manually opened Windows Terminal. Validates realized values and "
            "CFturbo's automatic adjustments in .cft-res and the saved project."
        ),
    )
    def cft_apply_updates(
        updates: Annotated[
            dict[str, float | int],
            Field(
                description=(
                    "Map of semantic parameter ids from cft_parameters to numeric values in each id's declared unit"
                )
            ),
        ],
        source_cft: Annotated[
            str | None,
            Field(
                description=(
                    "Absolute path to an existing CFturbo .cft project; optional when parent_design_id is supplied"
                )
            ),
        ] = None,
        parent_design_id: Annotated[
            str | None,
            Field(
                pattern=DESIGN_ID_PATTERN,
                description=(
                    "Optional immutable parent design; pins its snapshot and records the updated design as its child"
                ),
            ),
        ] = None,
        label: Annotated[
            str | None,
            Field(description="Optional label for the recorded child design"),
        ] = None,
        timeout_s: Annotated[
            int, Field(ge=5, le=900, description="Maximum wall time for the CFturbo batch process")
        ] = 120,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_update(
                updates,
                source_cft=source_cft,
                parent_design_id=parent_design_id,
                label=label,
                timeout_s=timeout_s,
            )
            return _submitted(job, runtime)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="cft_export_simerics",
        description=(
            "Submit a CFturbo Simerics export and return a job_id plus terminal_command immediately. "
            "Run terminal_command in a manually opened Windows Terminal; the one-shot worker exits "
            "after the job. Validates the pinned source, completion log and generated .spro/.sdsp/STL "
            "files. With design_id it exports that stored Design and records the successful export "
            "and design provenance for downstream prepare/adopt/run traceability."
        ),
    )
    def cft_export_simerics(
        source_cft: Annotated[
            str | None,
            Field(
                description=("Absolute path to an existing CFturbo .cft project; optional when design_id is supplied")
            ),
        ] = None,
        design_id: Annotated[
            str | None,
            Field(
                pattern=DESIGN_ID_PATTERN,
                description=(
                    "Optional stored Design origin. Exports its immutable snapshot and records a "
                    "successful export/provenance link; if source_cft is also supplied its bytes must match"
                ),
            ),
        ] = None,
        timeout_s: Annotated[
            int, Field(ge=5, le=900, description="Maximum wall time for the CFturbo export process")
        ] = 240,
    ) -> dict[str, Any]:
        try:
            job = runtime.cfturbo.submit_export(source_cft, design_id=design_id, timeout_s=timeout_s)
            return _submitted(job, runtime)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
