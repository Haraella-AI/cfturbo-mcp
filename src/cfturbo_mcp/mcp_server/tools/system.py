"""System tools available in the first milestone."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, StringConstraints

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError

JobId = Annotated[str, StringConstraints(pattern=r"^job_[0-9a-f]{16}$")]


def register_system_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="env_preflight",
        description="Check the local MCP runtime and configured CFturbo/Simerics executables. Returns checks, paths and capability flags. Call this before attempting automation.",
    )
    def env_preflight() -> dict[str, Any]:
        return runtime.preflight.run().model_dump(mode="json")

    @server.tool(
        name="job_get",
        description="Read a durable job by id. Returns state, stage, bounded event summaries, artifacts, terminal flag and next_poll_ms. Job artifacts remain files on disk.",
    )
    def job_get(
        job_id: Annotated[JobId, Field(description="Job id returned when asynchronous work was submitted")],
    ) -> dict[str, Any]:
        try:
            return runtime.jobs.get_view(job_id)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="job_cancel",
        description="Request cancellation of a durable job. Queued jobs are cancelled immediately. For a running job this records cancel_requested; the current CFturbo terminal worker does not yet interrupt an in-flight CFturbo process, so running cancellation is not guaranteed.",
    )
    def job_cancel(
        job_id: Annotated[JobId, Field(description="Job id to cancel")],
    ) -> dict[str, Any]:
        try:
            return runtime.jobs.cancel_view(job_id)
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
