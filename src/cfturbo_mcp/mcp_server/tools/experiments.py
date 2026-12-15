"""Performance curve experiment tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError


def register_experiment_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(
        name="pump_curve_run",
        description=(
            "Submit exactly one asynchronous fixed-mesh multi-flow experiment for model-supplied "
            "flows/iterations/save interval. Each point edits only vflow_out and runs once (no "
            "automatic continuation). This call returns only a submission acknowledgement; poll "
            "job_get, then call sim_get_results for raw metrics, stability statistics and file "
            "references. The model decides whether to continue or interpret a curve."
        ),
    )
    def pump_curve_run(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        flow_rates_m3s: Annotated[
            list[float],
            Field(min_length=1, max_length=16, description="Distinct positive flow points in m³/s; sorted ascending"),
        ],
        iterations: Annotated[
            int,
            Field(
                ge=1, le=2000, description="Requested iterations per flow point; 10 is smoke, 500 is the export default"
            ),
        ] = 500,
        per_point_timeout_s: Annotated[
            int, Field(ge=10, le=3600, description="Wall timeout for each background solve")
        ] = 1200,
        recent_window: Annotated[
            int, Field(ge=2, le=500, description="Trailing iterations for stability statistics")
        ] = 20,
        save_result_interval: Annotated[
            int | None,
            Field(
                ge=1,
                le=100000,
                description=(
                    "Optional explicit save-result interval per point; omitted preserves each derived SPRO's value"
                ),
            ),
        ] = None,
    ) -> dict[str, Any]:
        try:
            job = runtime.experiments.submit_curve(
                source_spro,
                flow_rates_m3s,
                iterations=iterations,
                per_point_timeout_s=per_point_timeout_s,
                recent_window=recent_window,
                save_result_interval=save_result_interval,
            )
            return {
                "job_id": job.id,
                "state": job.state.value,
                "operation": job.operation,
                "resource": job.resource,
                "status_tool": "job_get",
                "next_poll_ms": 2000,
            }
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
