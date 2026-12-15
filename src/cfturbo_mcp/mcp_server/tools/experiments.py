"""Performance curve experiment tools."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError


def register_experiment_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(name="pump_curve_run", description="Submit an asynchronous multi-flow curve experiment on ONE fixed GUI-saved SGrd. Each flow derives an isolated SPRO by editing vflow_out only, runs background Simerics, parses metrics and tail stability, and verifies all points used the same SGrd hash. Optional max_continuations>0 automatically extends each mechanically valid but not-yet-stable point from its final .sres by continuation_increment total iterations (bounded), then merges full stage history for gating. Returns immediately; read via job_get / sim_get_results. Smoke or unstable points are explicitly not an engineering performance curve.")
    def pump_curve_run(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        flow_rates_m3s: Annotated[list[float], Field(min_length=1, max_length=16, description="Distinct positive flow points in m³/s; sorted ascending")],
        iterations: Annotated[int, Field(ge=1, le=2000, description="Requested iterations per flow point; 10 is smoke, 500 is the export default")] = 500,
        per_point_timeout_s: Annotated[int, Field(ge=10, le=3600, description="Wall timeout for each background solve")] = 1200,
        recent_window: Annotated[int, Field(ge=2, le=500, description="Trailing iterations for stability statistics")] = 20,
        max_continuations: Annotated[int, Field(ge=0, le=5, description="Maximum automatic .sres continuations per point when mechanically valid but not yet a stable review candidate; 0 disables")] = 0,
        continuation_increment: Annotated[int, Field(ge=1, le=2000, description="Total-iteration increment proposed by each automatic continuation; actual stage iterations = next total - current last iteration")] = 250,
    ) -> dict[str, Any]:
        try:
            job = runtime.experiments.submit_curve(
                source_spro, flow_rates_m3s, iterations=iterations,
                per_point_timeout_s=per_point_timeout_s, recent_window=recent_window,
                max_continuations=max_continuations, continuation_increment=continuation_increment,
            )
            return {"job_id": job.id, "state": job.state.value, "operation": job.operation,
                    "resource": job.resource, "status_tool": "job_get", "next_poll_ms": 2000}
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
