"""NPSH screening experiment tool."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from cfturbo_mcp.composition import Runtime
from cfturbo_mcp.domain.errors import CftError


def register_npsh_tools(server: MCPServer, runtime: Runtime) -> None:
    @server.tool(name="pump_npsh_run", description="Submit an asynchronous NPSH screening sweep on one fixed GUI-saved pump mesh. Each point changes only inlet total pressure to pt_in = p_vap + NPSHa*rho*g (absolute total pressure), runs background Simerics with optional bounded .sres continuations, and compares head to the highest-NPSHa reference. Reports a 3% head-drop bracket only if every point passes engineering stability and mass-balance gates; otherwise result is explicitly smoke/not authorized.")
    def pump_npsh_run(
        source_spro: Annotated[str, Field(description="Absolute path to GUI-saved mesh-ready SPRO")],
        npsha_values_m: Annotated[list[float], Field(min_length=1, max_length=16, description="Distinct positive NPSHa values in metres, evaluated high to low")],
        iterations: Annotated[int, Field(ge=1, le=2000, description="Initial iterations per point; 10 is smoke, 500 is engineering-oriented")] = 500,
        per_point_timeout_s: Annotated[int, Field(ge=10, le=3600, description="Wall timeout per solve stage")] = 1200,
        recent_window: Annotated[int, Field(ge=2, le=500, description="Trailing iterations for stability statistics")] = 20,
        max_continuations: Annotated[int, Field(ge=0, le=5, description="Maximum automatic continuations per NPSH point when not yet stable")] = 0,
        continuation_increment: Annotated[int, Field(ge=1, le=2000, description="Total-iteration increment per automatic continuation")] = 250,
        flow_rate_m3s: Annotated[float | None, Field(gt=0, description="Optional fixed flow override; default uses SPRO vflow_out")] = None,
    ) -> dict[str, Any]:
        try:
            job = runtime.npsh.submit_npsh(
                source_spro, npsha_values_m, iterations=iterations,
                per_point_timeout_s=per_point_timeout_s, recent_window=recent_window,
                max_continuations=max_continuations, continuation_increment=continuation_increment,
                flow_rate_m3s=flow_rate_m3s,
            )
            return {"job_id": job.id, "state": job.state.value, "operation": job.operation,
                    "resource": job.resource, "status_tool": "job_get", "next_poll_ms": 2000}
        except CftError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc
