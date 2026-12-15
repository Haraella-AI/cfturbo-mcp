"""System tools available in the first milestone."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field, StringConstraints

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError
from cfturbo_mcp.domain.presentation import strip_legacy_model_verdicts

JobId = Annotated[str, StringConstraints(pattern=r"^job_[0-9a-f]{16}$")]


def _public_view(view: dict[str, Any]) -> dict[str, Any]:
    if view.get("result") is not None:
        view["result"] = strip_legacy_model_verdicts(view["result"])
    return view


def register_system_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="env_preflight",
        description=(
            "Check the local MCP runtime and configured CFturbo/Simerics executables. Returns "
            "checks, paths and capability flags. Call this before attempting automation."
        ),
    )
    def env_preflight() -> dict[str, Any]:
        return runtime.preflight.run().model_dump(mode="json")

    @server.tool(
        name="job_get",
        description=(
            "Read a durable job by id. Returns state, stage, bounded event summaries, artifacts, "
            "terminal flag and next_poll_ms. Job artifacts remain files on disk."
        ),
    )
    def job_get(
        job_id: Annotated[JobId, Field(description="Job id returned when asynchronous work was submitted")],
    ) -> dict[str, Any]:
        try:
            return _public_view(runtime.jobs.get_view(job_id))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="job_cancel",
        description=(
            "Request cancellation of a durable job. Queued jobs are cancelled immediately. For a "
            "running job this records cancel_requested; cooperative workers stop at their next "
            "control check. CFturbo cancellation is confirmed by its interactive worker."
        ),
    )
    def job_cancel(
        job_id: Annotated[JobId, Field(description="Job id to cancel")],
    ) -> dict[str, Any]:
        try:
            return _public_view(runtime.jobs.cancel_view(job_id))
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
